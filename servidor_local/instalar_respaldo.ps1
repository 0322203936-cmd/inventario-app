# Registra la tarea diaria "Choferes Respaldo" (2:30 a.m.; si la PC estaba apagada, corre al prender).
$ErrorActionPreference = 'Stop'
$nombre = 'Choferes Respaldo'
$script = Join-Path $PSScriptRoot 'respaldo.ps1'
$accion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$hora = New-ScheduledTaskTrigger -Daily -At '2:30AM'
$ajustes = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 2) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 10)
$quien = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType S4U -RunLevel Limited
Register-ScheduledTask -TaskName $nombre -Action $accion -Trigger $hora -Settings $ajustes -Principal $quien -Description 'Respaldo diario de los gastos de choferes' -ErrorAction Stop | Out-Null
Start-ScheduledTask -TaskName $nombre -ErrorAction Stop
do { Start-Sleep -Seconds 1 } while ((Get-ScheduledTask -TaskName $nombre).State -eq 'Running')
$resultado = (Get-ScheduledTaskInfo -TaskName $nombre).LastTaskResult
if ($resultado -ne 0) { throw "La tarea quedo registrada, pero el respaldo de prueba fallo ($resultado). Ver C:\choferes-datos\respaldos\respaldos.log" }
Write-Host "Listo: respaldo diario programado y probado." -ForegroundColor Green