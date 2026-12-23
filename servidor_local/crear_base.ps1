# Crea la base "choferes" y su usuario en el PostgreSQL de esta PC, la carpeta de fotos y el .env.
# No borra ni cambia nada existente: si algo ya existe, se detiene.
# PostgreSQL pide la contrasena del administrador en pantalla; no se guarda.
param(
  [int]$Puerto = 5432,
  [string]$Admin = 'postgres',
  [string]$Datos = 'C:\choferes-datos',
  [string]$ArchivoEnv = (Join-Path (Split-Path -Parent $PSScriptRoot) '.env')
)
$ErrorActionPreference = 'Stop'
$psql = 'C:\Program Files\PostgreSQL\18\bin\psql.exe'
if (Test-Path $ArchivoEnv) { throw "Ya existe $ArchivoEnv. No se cambio nada." }

$bytes = New-Object byte[] 24
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($bytes); $rng.Dispose()
$clave = -join ($bytes | ForEach-Object { $_.ToString('x2') })

$sql = @'
\set ON_ERROR_STOP on
\getenv clave CHOFERES_CLAVE
SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'choferes_app')
    OR EXISTS (SELECT 1 FROM pg_database WHERE datname = 'choferes') AS existe \gset
\if :existe
  DO $$ BEGIN RAISE EXCEPTION 'La base o el usuario de choferes ya existe. No se cambio nada.'; END $$;
\endif
CREATE ROLE choferes_app LOGIN PASSWORD :'clave';
CREATE DATABASE choferes OWNER choferes_app ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE choferes FROM PUBLIC;
'@
$tmp = Join-Path $env:TEMP "choferes_$([guid]::NewGuid().ToString('N')).sql"
[IO.File]::WriteAllText($tmp, $sql)
try {
  $env:CHOFERES_CLAVE = $clave
  & $psql -X -q -h 127.0.0.1 -p $Puerto -U $Admin -d postgres -f $tmp
  if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear la base.' }
} finally {
  Remove-Item Env:\CHOFERES_CLAVE -ErrorAction SilentlyContinue
  Remove-Item $tmp -ErrorAction SilentlyContinue
}

$fotos = Join-Path $Datos 'fotos'
New-Item -ItemType Directory -Force $fotos | Out-Null
$url = "postgresql://choferes_app:$clave@127.0.0.1:$Puerto/choferes"
# DATABASE_URL tambien apunta aqui para que la copia de prueba nunca toque Neon.
[IO.File]::WriteAllText($ArchivoEnv, "GASTOS_DATABASE_URL=$url`nGASTOS_FOTOS_DIR=$($fotos -replace '\\','/')`nDATABASE_URL=$url`n")
Write-Host "Listo: base 'choferes' creada y fotos en $fotos"
