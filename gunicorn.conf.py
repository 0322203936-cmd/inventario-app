# Gunicorn lo lee solo al arrancar en Render. Antes se atendia una peticion a la vez y
# las fotos del reporte (cerca de 1 s cada una desde SharePoint) esperaban en fila.
# Un solo proceso: el cache de fotos vive en su memoria y lo comparten los hilos.
workers = 1
threads = 8
