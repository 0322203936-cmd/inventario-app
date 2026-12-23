# Mantiene prendido el programa de gastos (gastos_api.py) en 127.0.0.1:5056.
# Lo inicia la tarea "Choferes Servidor" (ver instalar_arranque.ps1). Publico por Tailscale en
# la ruta /choferes del puerto 8443
#   servidor_local\.apagar     apaga el programa y este ciclo
#   servidor_local\.reiniciar  reinicia el programa (para cargar codigo nuevo)
# Bitacoras: logs\servidor.log, logs\gastos.out.log, logs\gastos.err.log
$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
$Logs = Join-Path $Root 'logs'
New-Item -ItemType Directory -Force $Logs | Out-Null
$Apagar = Join-Path $PSScriptRoot '.apagar'
$Reiniciar = Join-Path $PSScriptRoot '.reiniciar'

function Log($msg) { "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $msg" | Add-Content -Path (Join-Path $Logs 'servidor.log') -Encoding utf8 }

# Solo una copia de este ciclo
$mutex = New-Object System.Threading.Mutex($false, 'Global\ChoferesServidor')
try { if (-not $mutex.WaitOne(0)) { exit 0 } } catch [System.Threading.AbandonedMutexException] { }

function Prender {
  foreach ($f in 'gastos.out.log', 'gastos.err.log') {
    $p = Join-Path $Logs $f
    if (Test-Path $p) { Move-Item $p "$p.anterior" -Force }
  }
  $env:PYTHONUNBUFFERED = '1'; $env:PYTHONUTF8 = '1'
  $proc = Start-Process -FilePath (Join-Path $Root '.venv\Scripts\python.exe') -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
    -ArgumentList '-m', 'waitress', '--listen=127.0.0.1:5056', '--threads=8', '--max-request-body-size=83886080', 'gastos_api:app' `
    -RedirectStandardOutput (Join-Path $Logs 'gastos.out.log') -RedirectStandardError (Join-Path $Logs 'gastos.err.log')
  $null = $proc.Handle
  Log "Programa de gastos prendido (proceso $($proc.Id))"
  return $proc
}

function Detener($proc) {
  if ($proc -and -not $proc.HasExited) { cmd /c "taskkill /PID $($proc.Id) /T /F" | Out-Null }
}

Remove-Item $Apagar, $Reiniciar -ErrorAction SilentlyContinue
Log 'Arranque'
$app = Prender
while ($true) {
  Start-Sleep -Seconds 2
  if (Test-Path $Apagar) {
    Remove-Item $Apagar -ErrorAction SilentlyContinue
    Log 'Apagado pedido'
    Detener $app
    break
  }
  if (Test-Path $Reiniciar) {
    Remove-Item $Reiniciar -ErrorAction SilentlyContinue
    Log 'Reinicio pedido'
    Detener $app
    Start-Sleep -Seconds 2
    $app = Prender
    continue
  }
  if ($app.HasExited) {
    Log "El programa se detuvo (codigo $($app.ExitCode)); se vuelve a prender en 5 s"
    Start-Sleep -Seconds 5
    $app = Prender
  }
}
$mutex.ReleaseMutex()
