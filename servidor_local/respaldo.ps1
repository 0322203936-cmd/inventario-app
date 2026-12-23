# Respaldo diario de los gastos de choferes (tarea "Choferes Respaldo", ver instalar_respaldo.ps1).
# Base: <Datos>\respaldos\choferes-AAAA-MM-DD-HHmmss.dump; se conservan los ultimos 30 archivos.
# Copia fuera de la PC: si el .env tiene RESPALDO_EXTERNO=<carpeta>, ahi se copian la base y las fotos.
# Las fotos nunca se borran de la copia externa. La base solo se lee.
# Recuperar en una base vacia:
#   pg_restore --no-owner --dbname=<conexion> <archivo.dump>
param(
  [string]$ArchivoEnv = (Join-Path (Split-Path -Parent $PSScriptRoot) '.env'),
  [string]$Datos = 'C:\choferes-datos',
  [string]$Externo = ''
)
$ErrorActionPreference = 'Stop'
$bin = 'C:\Program Files\PostgreSQL\18\bin'
$carpeta = Join-Path $Datos 'respaldos'
$log = Join-Path $carpeta 'respaldos.log'
New-Item -ItemType Directory -Force $carpeta | Out-Null

function Quitar-Viejos($donde) {
  Get-ChildItem $donde -Filter 'choferes-????-??-??-??????.dump' | Sort-Object Name -Descending |
    Select-Object -Skip 30 | Remove-Item
}

try {
  $conf = @{}
  Get-Content $ArchivoEnv | Where-Object { $_ -match '^(\w+)=(.*)$' } | ForEach-Object { $conf[$Matches[1]] = $Matches[2].Trim().Trim('"') }
  $uri = [Uri]$conf['GASTOS_DATABASE_URL']
  if ($uri.Host -notin '127.0.0.1', 'localhost') { throw 'GASTOS_DATABASE_URL no es la base de esta PC' }
  $usuario, $clave = $uri.UserInfo -split ':', 2
  $env:PGPASSWORD = [Uri]::UnescapeDataString([string]$clave)

  $final = Join-Path $carpeta "choferes-$(Get-Date -Format 'yyyy-MM-dd-HHmmss').dump"
  $temporal = "$final.incompleto"
  & "$bin\pg_dump.exe" -w -h 127.0.0.1 -p $uri.Port -U $usuario -Fc --no-owner --no-privileges -f $temporal $uri.AbsolutePath.Trim('/')
  if ($LASTEXITCODE -ne 0) { throw 'pg_dump fallo' }
  $lista = & "$bin\pg_restore.exe" --list $temporal
  if ($LASTEXITCODE -ne 0 -or -not ($lista -match 'TABLE DATA public gastos ') -or -not ($lista -match 'TABLE DATA public gastos_fotos ')) {
    throw 'el respaldo no se puede leer'
  }
  Move-Item $temporal $final
  Quitar-Viejos $carpeta
  $detalle = "$(Split-Path $final -Leaf) $((Get-Item $final).Length) bytes"

  if (-not $Externo) { $Externo = $conf['RESPALDO_EXTERNO'] }
  if ($Externo) {
    $baseExt = Join-Path $Externo 'base'
    New-Item -ItemType Directory -Force $baseExt | Out-Null
    $copia = Join-Path $baseExt (Split-Path $final -Leaf)
    Copy-Item $final "$copia.incompleto"
    if ((Get-FileHash "$copia.incompleto").Hash -ne (Get-FileHash $final).Hash) { throw 'la copia externa de la base quedo distinta' }
    Move-Item "$copia.incompleto" $copia
    & robocopy.exe $conf['GASTOS_FOTOS_DIR'].Replace('/', '\') (Join-Path $Externo 'fotos') /E /XF *.tmp /R:2 /W:5 /NP /NFL /NDL /NJH /NJS | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "no se copiaron todas las fotos (robocopy $LASTEXITCODE)" }
    Quitar-Viejos $baseExt
    $detalle += ' + copia externa'
  } else { $detalle += ' (SIN copia fuera de la PC)' }
  Add-Content $log "$(Get-Date -Format s) bien $detalle" -Encoding utf8
  exit 0
} catch {
  if ($temporal -and (Test-Path $temporal)) { Remove-Item $temporal }
  Add-Content $log "$(Get-Date -Format s) ERROR $_" -Encoding utf8
  Write-Error $_ -ErrorAction Continue
  exit 1
} finally { $env:PGPASSWORD = $null }
