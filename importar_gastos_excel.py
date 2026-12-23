"""Copia los gastos historicos de la hoja REPORTE-GASTOSAPP a PostgreSQL.

Simular:  python importar_gastos_excel.py "C:/ruta/Libro1.xlsx"
Guardar:  python importar_gastos_excel.py "C:/ruta/Libro1.xlsx" --guardar

Solo lee el Excel y nunca borra ni cambia lo que ya esta en la base. Se puede
repetir con un Excel mas nuevo: agrega los renglones que falten y, si uno ya
copiado cambio, se detiene sin guardar nada y dice cual. Requiere openpyxl.
Las fotos historicas no se mueven: se conserva su ruta de SharePoint.
"""
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

HOJA = "REPORTE-GASTOSAPP"
ENCABEZADOS = ["Fecha de registro", "Tienda", "Fecha del Gasto", "Usuario", "Categoria", "Monto",
               "Fotos", "Viaticos", "Comentarios", "Monto Tickets", "Monto Comentario"]


def _fecha(valor, formato):
    """Excel guardo volteados dia y mes cuando el dia era 12 o menos; aqui se corrige."""
    if isinstance(valor, (int, float)):
        valor = datetime(1899, 12, 30) + timedelta(days=valor)
    if isinstance(valor, datetime):
        return valor.replace(month=valor.day, day=valor.month)
    return datetime.strptime(str(valor).strip(), formato)


def _numero(valor):
    if valor is None or str(valor).strip() == "":
        return None
    numero = Decimal(str(valor).replace("$", "").replace(",", "").strip())
    if not numero.is_finite() or numero < 0:
        raise ValueError(f"monto no valido: {valor}")
    return numero.quantize(Decimal("0.01"))


def leer_excel(ruta):
    import openpyxl

    libro = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
    try:
        filas = list(libro[HOJA].iter_rows(values_only=True, max_col=len(ENCABEZADOS)))
    finally:
        libro.close()
    if [str(c or "").strip() for c in filas[0]] != ENCABEZADOS:
        raise SystemExit(f"Los encabezados de {HOJA} no son los esperados.")
    registros, errores = [], []
    for n, fila in enumerate(filas[1:], 2):
        if all(c is None or str(c).strip() == "" for c in fila):
            continue
        try:
            registro = {
                "envio_id": f"excel-gastosapp-fila-{n:06d}",
                "registrado_en": _fecha(fila[0], "%d/%m/%Y %H:%M").replace(tzinfo=timezone.utc),
                "tienda": str(fila[1] or "").strip(),
                "fecha_gasto": _fecha(fila[2], "%d/%m/%Y").date(),
                "usuario": str(fila[3] or "").strip(),
                "categoria": str(fila[4] or "").strip().upper(),
                "monto": _numero(fila[5]) or Decimal("0.00"),
                "monto_tickets": _numero(fila[9]),
                "monto_comentario": _numero(fila[10]),
                "viaticos": _numero(fila[7]) or None,
                "comentario": str(fila[8] or "").strip(),
            }
            if not (registro["tienda"] and registro["usuario"] and registro["categoria"]):
                raise ValueError("falta tienda, usuario o categoria")
            fotos = [f.strip() for f in str(fila[6] or "").split(",") if f.strip()]
            registros.append((n, registro, fotos))
        except Exception as e:
            errores.append(f"renglon {n}: {e}")
    if errores:
        raise SystemExit("No se copio nada. Revisar:\n" + "\n".join(errores))
    return registros


def importar(registros, guardar):
    """Todo o nada. Devuelve (nuevos, ya_estaban)."""
    import gastos_db

    nuevos = iguales = 0
    diferencias = []
    with gastos_db._get_pool().connection() as con:
        con.execute("SELECT pg_advisory_xact_lock(724002)")
        for n, registro, fotos in registros:
            columnas = list(registro)
            # Por envio_id solo: la categoria tambien pudo cambiar en el Excel.
            actual = con.execute(
                f"SELECT id, {', '.join(columnas)} FROM gastos WHERE envio_id = %s", [registro["envio_id"]]
            ).fetchone()
            if actual:
                rutas = [f["ruta"] for f in con.execute(
                    "SELECT ruta FROM gastos_fotos WHERE gasto_id = %s ORDER BY posicion", [actual["id"]])]
                cambios = [c for c in columnas if actual[c] != registro[c]] + (["fotos"] if rutas != fotos else [])
                if cambios:
                    diferencias.append(f"renglon {n}: {', '.join(cambios)}")
                iguales += 1
                continue
            nuevos += 1
            if not guardar:
                continue
            gasto_id = con.execute(
                f"INSERT INTO gastos ({', '.join(columnas)}) VALUES ({', '.join(['%s'] * len(columnas))}) RETURNING id",
                list(registro.values()),
            ).fetchone()["id"]
            for posicion, ruta in enumerate(fotos, 1):
                con.execute("INSERT INTO gastos_fotos (gasto_id, posicion, ruta) VALUES (%s,%s,%s)",
                            [gasto_id, posicion, ruta])
        if diferencias:
            raise SystemExit("No se copio nada. Estos ya estaban y son distintos:\n" + "\n".join(diferencias))
    return nuevos, iguales


if __name__ == "__main__":
    argumentos = [a for a in sys.argv[1:] if a != "--guardar"]
    if len(argumentos) != 1:
        raise SystemExit(__doc__)
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).with_name(".env"))
    guardar = "--guardar" in sys.argv
    registros = leer_excel(argumentos[0])
    nuevos, iguales = importar(registros, guardar)
    print(f"Renglones: {len(registros)}  Total: ${sum(r['monto'] for _, r, _ in registros):,}  "
          f"Fotos: {sum(len(f) for _, _, f in registros)}")
    print(f"{'Copiados' if guardar else 'Por copiar (simulacion)'}: {nuevos}  Ya estaban: {iguales}")
