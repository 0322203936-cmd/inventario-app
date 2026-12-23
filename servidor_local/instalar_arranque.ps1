# Correr una vez como administrador:
#   * PostgreSQL arranca solo con la PC (no se reinicia ni se cambia nada mas de el)
#   * tarea "Choferes Servidor": prende el programa de gastos al prender la PC, sin ventana
# No toca las tareas de las otras apps.
$ErrorActionPreference = 'Stop'
$quien = [Security.Principal.WindowsIdentity]::GetCurrent()
if (-not ([Security.Principal.WindowsPrincipal]$quien).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
  throw 'Hay que correrlo como administrador. No se cambio nada.'
}
$nombre = 'Choferes Servidor'
$Root = Split-Path -Parent $PSScriptRoot

Set-Service -Name 'postgresql-x64-18' -StartupType Automatic -ErrorAction Stop

$accion = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $Root `
  -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSScriptRoot\servidor.ps1`""
$ajustes = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
  -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
$principal = New-ScheduledTaskPrincipal -UserId $quien.Name -LogonType S4U -RunLevel Limited
Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger (New-ScheduledTaskTrigger -AtStartup) `
  -Principal $principal -Settings $ajustes -Force -ErrorAction Stop | Out-Null
Start-ScheduledTask -TaskName $nombre -ErrorAction Stop

for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 1
  try { if ((Invoke-RestMethod 'http://127.0.0.1:5056/v1/estado' -TimeoutSec 2).ok) { $bien = $true; break } } catch { }
}
if (-not $bien) { throw "La tarea quedo registrada, pero el programa no contesto. Ver $Root\logs" }
Write-Host 'Listo: el programa de gastos y PostgreSQL arrancan con la PC.' -ForegroundColor Green
