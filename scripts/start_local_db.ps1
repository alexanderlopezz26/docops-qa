param(
    [string]$PostgresBin = 'C:/Program Files/PostgreSQL/18/bin',
    [ValidateRange(1024, 65535)][int]$Port = 56438
)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '../.runtime'
$runtime = (New-Item -ItemType Directory -Force $runtime).FullName
$data = Join-Path $runtime 'postgres'
$config = Join-Path $runtime 'local-env.ps1'
$adminConfig = Join-Path $runtime 'postgres-admin.txt'
if (Test-Path $config) {
    . $config
    $Port = [int]$env:DOCOPS_DB_PORT
}

function Invoke-Postgres([string]$Program, [string[]]$Arguments) {
    & (Join-Path $PostgresBin "$Program.exe") @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit code $LASTEXITCODE" }
}

if (-not (Test-Path (Join-Path $data 'PG_VERSION'))) {
    if (-not (Test-Path $adminConfig)) {
        [IO.File]::WriteAllText($adminConfig, [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)))
    }
    Invoke-Postgres 'initdb' @('-D', $data, '-U', 'docops_local_admin', '--auth=scram-sha-256',
        '--pwfile', $adminConfig, '--encoding=UTF8', '--locale=C')
}
& (Join-Path $PostgresBin 'pg_ctl.exe') status -D $data *> $null
if ($LASTEXITCODE -ne 0) {
    Invoke-Postgres 'pg_ctl' @('start', '-w', '-D', $data, '-l', (Join-Path $runtime 'postgres.log'),
        '-o', "-h 127.0.0.1 -p $Port")
}
if (-not (Test-Path $config)) {
    $dbPassword = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    $secret = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(40))
    $previousPassword = $env:PGPASSWORD
    try {
        $env:PGPASSWORD = [IO.File]::ReadAllText($adminConfig)
        $server = @('-h', '127.0.0.1', '-p', "$Port", '-U', 'docops_local_admin', '-d', 'postgres',
            '-X', '-q', '-v', 'ON_ERROR_STOP=1')
        # Read SQL on stdin so the generated password stays out of process arguments.
        @"
SELECT 'CREATE ROLE docops_qa LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'docops_qa') \gexec
ALTER ROLE docops_qa PASSWORD '$dbPassword';
ALTER ROLE docops_qa NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
SELECT 'CREATE DATABASE docops_qa OWNER docops_qa'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'docops_qa') \gexec
"@ | & (Join-Path $PostgresBin 'psql.exe') @server
        if ($LASTEXITCODE -ne 0) { throw 'Failed to provision the isolated DocOps database' }
    } finally {
        $env:PGPASSWORD = $previousPassword
    }
    $settings = @"
`$env:DOCOPS_DB_PORT = '$Port'
`$env:DOCOPS_DB_NAME = 'docops_qa'
`$env:DOCOPS_DB_USER = 'docops_qa'
`$env:DOCOPS_DB_PASSWORD = '$dbPassword'
`$env:DOCOPS_SECRET_KEY = '$secret'
`$env:DOCOPS_DEBUG = '1'
"@
    [IO.File]::WriteAllText($config, $settings)
}

if ((Test-Path $config) -and (Test-Path $adminConfig)) {
    . $config
    $previousPassword = $env:PGPASSWORD
    try {
        $env:PGPASSWORD = [IO.File]::ReadAllText($adminConfig)
        $server = @('-h', '127.0.0.1', '-p', "$Port", '-U', 'docops_local_admin', '-d', 'postgres',
            '-X', '-q', '-v', 'ON_ERROR_STOP=1')
        "ALTER ROLE docops_qa NOCREATEDB;" |
            & (Join-Path $PostgresBin 'psql.exe') @server
        if ($LASTEXITCODE -ne 0) {
            throw 'Failed to remove database-creation privileges from the application role.'
        }
    }
    finally {
        $env:PGPASSWORD = $previousPassword
    }
}
Write-Output 'Load .runtime/local-env.ps1 into the application shell.'
