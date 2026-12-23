"""Gastos de choferes en PostgreSQL, con las fotos en una carpeta del servidor.

Se activa solo si existe GASTOS_DATABASE_URL. Sin esa variable la app sigue
usando el Excel de SharePoint como siempre.

Las fotos se guardan como archivos en GASTOS_FOTOS_DIR; en la base solo queda
su ruta relativa con el prefijo "pc:" (ej. pc:gastos/2026-12/<archivo>.jpg).
Las fotos anteriores conservan en la base su ruta original de SharePoint o
Supabase; su copia esta en la subcarpeta "historico".
"""
import base64
import binascii
import os
import re
import threading
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import unquote

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

PREFIJO = "pc:"
SHAREPOINT_GASTOS = "requerimiento vs proyeccion/WALMEX/Gastos/"
SUPABASE_GASTOS = "/storage/v1/object/public/gastos-fotos/"
CATEGORIAS = ("casetas", "comida", "otros")
ZONA = "America/Tijuana"
MAX_FOTO_BYTES = 15 * 1024 * 1024

ESQUEMA = """
CREATE TABLE IF NOT EXISTS gastos (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    envio_id         TEXT NOT NULL,
    registrado_en    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    tienda           TEXT NOT NULL,
    fecha_gasto      DATE NOT NULL,
    usuario          TEXT NOT NULL,
    categoria        TEXT NOT NULL,
    monto            NUMERIC(12,2) NOT NULL DEFAULT 0,
    monto_tickets    NUMERIC(12,2),
    monto_comentario NUMERIC(12,2),
    viaticos         NUMERIC(12,2),
    comentario       TEXT NOT NULL DEFAULT '',
    actualizado_en   TIMESTAMPTZ,
    UNIQUE (envio_id, categoria)
);
CREATE INDEX IF NOT EXISTS gastos_grupo_idx ON gastos (tienda, fecha_gasto, usuario);
CREATE TABLE IF NOT EXISTS gastos_fotos (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gasto_id     BIGINT NOT NULL REFERENCES gastos(id),
    posicion     INTEGER NOT NULL,
    ruta         TEXT NOT NULL UNIQUE,
    eliminada_en TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS gastos_fotos_gasto_idx ON gastos_fotos (gasto_id);
"""

_pool = None
_pool_lock = threading.Lock()


class DatosInvalidos(ValueError):
    """La captura no se puede guardar tal como llego."""


def activo():
    return bool(os.environ.get("GASTOS_DATABASE_URL"))


def carpeta_fotos():
    valor = os.environ.get("GASTOS_FOTOS_DIR")
    if not valor:
        raise RuntimeError("Falta configurar GASTOS_FOTOS_DIR.")
    return Path(valor).resolve()


def _get_pool():
    global _pool
    with _pool_lock:
        if _pool is None:
            pool = ConnectionPool(
                conninfo=os.environ["GASTOS_DATABASE_URL"],
                min_size=0, max_size=5, timeout=10, max_idle=300,
                kwargs={"row_factory": dict_row}, open=True,
            )
            try:
                with pool.connection() as con:
                    con.execute("SELECT pg_advisory_xact_lock(724001)")
                    con.execute(ESQUEMA)
            except Exception:
                pool.close()
                raise
            _pool = pool
        return _pool


# ── Validacion ────────────────────────────────────────────────────────────────

def _fecha(valor):
    texto = str(valor or "").strip()
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    raise DatosInvalidos(f"La fecha del gasto no es valida: {texto or 'vacia'}")


def _monto(valor, nombre="monto"):
    if valor is None or valor == "":
        return Decimal("0.00")
    try:
        numero = Decimal(str(valor)).quantize(Decimal("0.01"))
    except InvalidOperation:
        raise DatosInvalidos(f"El {nombre} no es un numero valido.")
    if not numero.is_finite() or numero < 0 or numero >= Decimal("10000000000"):
        raise DatosInvalidos(f"El {nombre} no es valido.")
    return numero


def _foto(valor):
    texto = str(valor or "")
    if texto.startswith("data:"):
        texto = texto.partition(",")[2]
    try:
        contenido = base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        raise DatosInvalidos("Una de las fotos llego danada.")
    if not contenido.startswith(b"\xff\xd8\xff"):
        raise DatosInvalidos("Una de las fotos no es una imagen JPG valida.")
    if len(contenido) > MAX_FOTO_BYTES:
        raise DatosInvalidos("Una de las fotos es demasiado grande.")
    return contenido


def _preparar(pendiente):
    """Revisa toda la captura antes de escribir nada."""
    if not isinstance(pendiente, dict):
        raise DatosInvalidos("Formato invalido.")
    envio = str(pendiente.get("envio_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{16,64}", envio):
        raise DatosInvalidos("La app se actualizo. Cierrala, vuelve a abrirla e intenta de nuevo.")
    tienda = str(pendiente.get("tienda") or "").strip()
    usuario = str(pendiente.get("usuario") or "").strip()
    if not tienda or not usuario:
        raise DatosInvalidos("Faltan la tienda o el usuario.")

    renglones = []
    for categoria in CATEGORIAS:
        datos = pendiente.get(categoria) or {}
        fotos = [_foto(f) for f in (datos.get("fotos") or [])]
        comentario = str(datos.get("comentario") or "").strip()
        tickets, extra = datos.get("monto_tickets"), datos.get("monto_comentario")
        if tickets is None and extra is None:
            # La pantalla actual solo manda "monto", que es el del comentario.
            tickets, extra = Decimal("0.00"), _monto(datos.get("monto"))
        else:
            tickets, extra = _monto(tickets), _monto(extra)
        if not fotos and not comentario and tickets + extra == 0:
            continue
        renglones.append((categoria.upper(), tickets, extra, comentario, fotos))
    if not renglones:
        raise DatosInvalidos("La captura no trae fotos, montos ni comentarios.")
    return envio, tienda, usuario, _fecha(pendiente.get("fecha")), renglones


# ── Guardar ───────────────────────────────────────────────────────────────────

def _escribir_foto(ruta_relativa, contenido):
    destino = carpeta_fotos() / ruta_relativa
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_name(f"{destino.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(temporal, "wb") as archivo:
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, destino)
    finally:
        temporal.unlink(missing_ok=True)
    return destino


def guardar_gasto(pendiente):
    """Guarda una captura completa o nada. True si es nueva, False si ya estaba."""
    envio, tienda, usuario, fecha, renglones = _preparar(pendiente)
    escritas = []
    try:
        with _get_pool().connection() as con:
            # Dos envios iguales al mismo tiempo se atienden uno tras otro.
            con.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", [envio])
            if con.execute("SELECT 1 FROM gastos WHERE envio_id = %s LIMIT 1", [envio]).fetchone():
                return False
            mes = date.today().strftime("%Y-%m")
            for categoria, tickets, extra, comentario, fotos in renglones:
                gasto_id = con.execute(
                    """INSERT INTO gastos (envio_id, tienda, fecha_gasto, usuario, categoria,
                                           monto, monto_tickets, monto_comentario, comentario)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                    [envio, tienda, fecha, usuario, categoria,
                     tickets + extra, tickets, extra, comentario],
                ).fetchone()["id"]
                for n, contenido in enumerate(fotos, 1):
                    relativa = f"gastos/{mes}/gasto_{gasto_id}_{envio[:8]}_{n}.jpg"
                    escritas.append(_escribir_foto(relativa, contenido))
                    con.execute(
                        "INSERT INTO gastos_fotos (gasto_id, posicion, ruta) VALUES (%s,%s,%s)",
                        [gasto_id, n, PREFIJO + relativa],
                    )
        return True
    except Exception:
        # La base ya deshizo todo; se quitan solo las fotos de este intento.
        for archivo in escritas:
            archivo.unlink(missing_ok=True)
        raise


# ── Reporte ───────────────────────────────────────────────────────────────────

def obtener_reporte():
    """Gastos agrupados por tienda, fecha y usuario, como los espera reporte.html."""
    with _get_pool().connection() as con:
        filas = con.execute(
            """SELECT g.*, g.registrado_en AT TIME ZONE %s AS registrado_local,
                      COALESCE((SELECT array_agg(f.ruta ORDER BY f.posicion) FROM gastos_fotos f
                                 WHERE f.gasto_id = g.id AND f.eliminada_en IS NULL),
                               ARRAY[]::text[]) AS fotos
                 FROM gastos g ORDER BY g.id""",
            [ZONA],
        ).fetchall()

    grupos = {}
    for f in filas:
        clave = (f["tienda"], f["fecha_gasto"], f["usuario"])
        g = grupos.setdefault(clave, {
            "tienda": f["tienda"], "usuario": f["usuario"],
            "fecha": f["fecha_gasto"].strftime("%d/%m/%Y"),
            "categoria": [], "monto": 0.0, "fotos": [], "viaticos": None,
            "comentarios": [], "detalles": {}, "row_nums": [],
        })
        monto = float(f["monto"])
        g["fecha_reg"] = f["registrado_local"].strftime("%d/%m/%Y %H:%M")
        g["monto"] += monto
        g["fotos"].extend(f["fotos"])
        g["row_nums"].append(f["id"])
        if f["viaticos"] is not None:
            g["viaticos"] = float(f["viaticos"])

        if f["categoria"] not in g["detalles"]:
            g["categoria"].append(f["categoria"])
            g["detalles"][f["categoria"]] = {
                "monto": 0.0, "fotos": [], "comentarios": [], "comentario_items": [],
                "monto_tickets": None, "monto_comentario": None,
                "desglose_completo": True, "row_nums": [],
            }
        d = g["detalles"][f["categoria"]]
        d["monto"] += monto
        d["fotos"].extend(f["fotos"])
        d["row_nums"].append(f["id"])
        if f["monto_tickets"] is None or f["monto_comentario"] is None:
            d["desglose_completo"] = False
        else:
            d["monto_tickets"] = (d["monto_tickets"] or 0.0) + float(f["monto_tickets"])
            d["monto_comentario"] = (d["monto_comentario"] or 0.0) + float(f["monto_comentario"])
        if f["comentario"]:
            extra = f["monto_comentario"] if f["monto_comentario"] is not None else f["monto"]
            g["comentarios"].append(f["comentario"])
            d["comentarios"].append(f["comentario"])
            d["comentario_items"].append({"texto": f["comentario"], "monto": float(extra)})
    return list(reversed(list(grupos.values())))


def editar_gasto(categorias, viaticos=None):
    """Actualiza montos y viaticos de un grupo. Se aplica todo o nada."""
    cambios = []
    for nombre, datos in categorias.items():
        ids = sorted({int(i) for i in datos.get("row_nums", [])})
        if not ids:
            continue
        total = _monto(datos.get("monto"))
        tickets = extra = None
        if "monto_tickets" in datos and "monto_comentario" in datos:
            tickets, extra = _monto(datos["monto_tickets"]), _monto(datos["monto_comentario"])
        cambios.append((nombre, ids, total, tickets, extra))
    if not cambios:
        raise DatosInvalidos("No hay gastos para editar.")
    todos = sorted(i for c in cambios for i in c[1])

    with _get_pool().connection() as con:
        filas = con.execute(
            "SELECT id, tienda, fecha_gasto, usuario, categoria FROM gastos WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
            [todos],
        ).fetchall()
        categoria_de = {f["id"]: f["categoria"] for f in filas}
        grupos = {(f["tienda"], f["fecha_gasto"], f["usuario"]) for f in filas}
        if len(grupos) != 1 or any(categoria_de.get(i) != n for n, ids, *_ in cambios for i in ids):
            raise DatosInvalidos("El gasto cambio. Actualiza la pagina e intenta de nuevo.")
        if viaticos is not None:
            con.execute(
                "UPDATE gastos SET viaticos = %s, actualizado_en = NOW() WHERE id = %s",
                [_monto(viaticos, "viatico"), todos[0]],
            )
        for _, ids, total, tickets, extra in cambios:
            # El total queda en el primer renglon y los demas en cero, igual que en el Excel.
            for i in ids:
                primero = i == ids[0]
                con.execute(
                    "UPDATE gastos SET monto = %s, actualizado_en = NOW() WHERE id = %s",
                    [total if primero else 0, i],
                )
                if tickets is not None:
                    con.execute(
                        "UPDATE gastos SET monto_tickets = %s, monto_comentario = %s WHERE id = %s",
                        [tickets if primero else 0, extra if primero else 0, i],
                    )


# ── Fotos ─────────────────────────────────────────────────────────────────────

def _archivo_relativo(ruta):
    """Donde esta la foto dentro de GASTOS_FOTOS_DIR."""
    if ruta.startswith(PREFIJO):
        return ruta[len(PREFIJO):]
    if SUPABASE_GASTOS in ruta:
        ruta = unquote(ruta.split(SUPABASE_GASTOS, 1)[1].split("?", 1)[0])
    return "historico/" + ruta.lstrip("/").removeprefix(SHAREPOINT_GASTOS)


def _miniatura(contenido, lado=360, calidad=68):
    import cv2
    import numpy as np
    imagen = cv2.imdecode(np.frombuffer(contenido, dtype=np.uint8), cv2.IMREAD_COLOR)
    if imagen is None:
        return contenido
    alto, ancho = imagen.shape[:2]
    escala = min(1.0, lado / max(alto, ancho))
    if escala < 1.0:
        imagen = cv2.resize(imagen, (max(1, round(ancho * escala)), max(1, round(alto * escala))),
                            interpolation=cv2.INTER_AREA)
    ok, chica = cv2.imencode(".jpg", imagen, [cv2.IMWRITE_JPEG_QUALITY, calidad])
    return chica.tobytes() if ok else contenido


def leer_foto(ruta, miniatura=False):
    """Contenido de una foto registrada, o None. Nunca abre archivos que no esten en la base."""
    with _get_pool().connection() as con:
        if not con.execute(
            "SELECT 1 FROM gastos_fotos WHERE ruta = %s AND eliminada_en IS NULL", [ruta]
        ).fetchone():
            return None
    base = carpeta_fotos()
    archivo = (base / _archivo_relativo(ruta)).resolve()
    if not archivo.is_relative_to(base) or not archivo.is_file():
        return None
    contenido = archivo.read_bytes()
    return _miniatura(contenido) if miniatura else contenido


def eliminar_foto(ruta):
    """La oculta del reporte; el archivo se conserva."""
    with _get_pool().connection() as con:
        return con.execute(
            "UPDATE gastos_fotos SET eliminada_en = NOW() WHERE ruta = %s AND eliminada_en IS NULL",
            [ruta],
        ).rowcount == 1


# ── Walmex ────────────────────────────────────────────────────────────────────

def totales_walmex():
    """Lo unico que Walmex necesita: cuanto se gasto por fecha, ruta y categoria."""
    with _get_pool().connection() as con:
        filas = con.execute(
            """SELECT fecha_gasto, tienda, categoria, SUM(monto) AS monto
                 FROM gastos GROUP BY 1, 2, 3 HAVING SUM(monto) > 0 ORDER BY 1, 2, 3"""
        ).fetchall()
    return [{"fecha": f["fecha_gasto"].isoformat(), "tienda": f["tienda"],
             "categoria": f["categoria"], "monto": float(f["monto"])} for f in filas]
