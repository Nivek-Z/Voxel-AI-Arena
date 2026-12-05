[CmdletBinding()]
param(
    [switch]$Dev,
    [switch]$WithDemoMatches,
    [string]$MySqlHome = 'D:\mysql-8.4'
)

$ErrorActionPreference = 'Stop'
$backend = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'
$venv = Join-Path $backend '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

function Invoke-Checked {
    param([string]$Executable, [string[]]$Arguments)
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable exited with code $LASTEXITCODE."
    }
}

if (-not (Test-Path -LiteralPath $python)) {
    Invoke-Checked 'python.exe' @('-m', 'venv', $venv)
}

& $python -c 'import django, rest_framework, corsheaders, dotenv, MySQLdb; from PIL import Image' 2>$null
if ($LASTEXITCODE -ne 0) {
    Invoke-Checked $python @('-m', 'pip', 'install', '--only-binary=mysqlclient', '-r', (Join-Path $backend 'requirements.txt'))
}

$mysqlConfigDir = Join-Path $PSScriptRoot '.tools\mysql'
$mysqlConfig = Join-Path $mysqlConfigDir 'my.ini'
if (Test-Path -LiteralPath $mysqlConfig) {
    $portLine = Select-String -LiteralPath $mysqlConfig -Pattern '^\s*port\s*=\s*(\d+)\s*$' | Select-Object -First 1
    if (-not $portLine) {
        throw "Missing MySQL port in $mysqlConfig."
    }
    $mysqlPort = $portLine.Matches[0].Groups[1].Value
    $mysqlAdmin = Join-Path $MySqlHome 'bin\mysqladmin.exe'
    $pingArguments = @('--no-defaults', '--no-login-paths', '--protocol=TCP', '--host=127.0.0.1', "--port=$mysqlPort", '--user=root', '--connect-timeout=1', '--silent', 'ping')
    $mysqlReady = $false
    $server = $null

    for ($attempt = 0; $attempt -lt 25; $attempt++) {
        & $mysqlAdmin @pingArguments 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) {
            $mysqlReady = $true
            break
        }
        if ($null -eq $server) {
            $mysqld = Join-Path $MySqlHome 'bin\mysqld.exe'
            # The Windows MySQL client and server can open relative option file
            # paths even when the workspace name contains non-ASCII characters.
            $server = Start-Process -FilePath $mysqld -ArgumentList '--defaults-file=.\my.ini', '--no-monitor' -WorkingDirectory $mysqlConfigDir -WindowStyle Hidden -PassThru
        } elseif ($server.HasExited) {
            break
        }
        Start-Sleep -Milliseconds 400
    }
    if (-not $mysqlReady) {
        throw "MySQL on port $mysqlPort did not start. Check the MySQL error log in its data directory."
    }
}

Push-Location -LiteralPath $frontend
try {
    if (-not (Test-Path -LiteralPath 'node_modules\.bin\vite.cmd')) {
        Invoke-Checked 'npm.cmd' @('ci')
    }
    if (-not $Dev) {
        Invoke-Checked 'npm.cmd' @('run', 'build')
    }
} finally {
    Pop-Location
}

Push-Location -LiteralPath $backend
try {
    Invoke-Checked $python @('manage.py', 'migrate', '--noinput')
    $seedArguments = @('manage.py', 'seed_platform')
    if (-not $WithDemoMatches) {
        $seedArguments += '--skip-matches'
    }
    Invoke-Checked $python $seedArguments

    if ($Dev) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
        try {
            $listener.Start()
            $vitePort = $listener.LocalEndpoint.Port
        } finally {
            $listener.Stop()
        }
        $logs = Join-Path $PSScriptRoot '.tools'
        New-Item -ItemType Directory -Path $logs -Force | Out-Null
        $django = Start-Process -FilePath $python -ArgumentList 'manage.py', 'runserver', '127.0.0.1:8000' -WorkingDirectory $backend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $logs 'django-dev.log') -RedirectStandardError (Join-Path $logs 'django-dev.err')
        Push-Location -LiteralPath $frontend
        try {
            Invoke-Checked 'npm.cmd' @('run', 'dev', '--', '--host', '127.0.0.1', '--port', $vitePort)
        } finally {
            Pop-Location
            if (-not $django.HasExited) {
                & taskkill.exe /PID $django.Id /T /F | Out-Null
            }
        }
    } else {
        Write-Host 'Voxel AI Arena: http://127.0.0.1:8000'
        Invoke-Checked $python @('manage.py', 'runserver', '127.0.0.1:8000', '--noreload')
    }
} finally {
    Pop-Location
}
