<#
.SYNOPSIS
Prepare or run ClinLoop's local demo.

.DESCRIPTION
Run install and seed once, then run api, worker, and web in separate
PowerShell windows. Stop each foreground process with Ctrl+C.

.PARAMETER Command
install installs the Python and locked Web dependencies.
seed migrates the SQLite database and registers the two synthetic encounters.
api, worker, web, and mcp start the corresponding local processes.

.PARAMETER DatabasePath
SQLite file for seed, api, and worker. Use the same path for each command.
Relative paths start at the repository root. Use a new path for a fresh demo.

.PARAMETER ApiPort
Port used by the API and the Web proxy. Pass the same port to api and web.

.PARAMETER WebPort
Port used by the Web workspace.

.PARAMETER McpPort
Port used by the optional read service.

.PARAMETER Python
Python executable to use. Relative paths start at the repository root.
During install it is used to create .venv. Later calls default to .venv.

.PARAMETER Dev
Install the development dependency group with pytest and Ruff.

.EXAMPLE
./scripts/dev.ps1 seed -DatabasePath 'artifacts/demo-run-2.sqlite3'
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position = 0)]
    [ValidateSet('install', 'seed', 'api', 'worker', 'web', 'mcp')]
    [string] $Command,

    [string] $DatabasePath = 'artifacts/demo.sqlite3',

    [ValidateRange(1, 65535)]
    [int] $ApiPort = 8000,

    [ValidateRange(1, 65535)]
    [int] $WebPort = 5173,
    [ValidateRange(1, 65535)]
    [int] $McpPort = 8001,

    [string] $Python,
    [switch] $Dev
)

$ErrorActionPreference = 'Stop'
$repository = Split-Path -Parent $PSScriptRoot
$virtualEnvironment = Join-Path $repository '.venv'
$localPython = Join-Path $virtualEnvironment 'Scripts/python.exe'
$localApi = "http://127.0.0.1:$ApiPort"
$savedEnvironment = @{}

function Invoke-NativeCommand {
    param(
        [string] $Executable,
        [string[]] $Arguments
    )
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Executable exited with code $LASTEXITCODE."
    }
}

function Test-PythonVersion {
    param(
        [string] $Executable,
        [string[]] $LauncherArguments = @()
    )
    if (-not (Get-Command $Executable -ErrorAction SilentlyContinue)) {
        return $false
    }
    # A missing launcher version can write to stderr in Windows PowerShell 5.1.
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    & $Executable @LauncherArguments -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>$null
    return $LASTEXITCODE -eq 0
}

Push-Location -LiteralPath $repository
try {
    if ($Command -eq 'install') {
        if ($Python -or -not (Test-PythonVersion $localPython)) {
            $launcherArguments = @()
            if ($Python) {
                if (-not (Test-PythonVersion $Python)) {
                    throw "Python 3.12+ required. Supply a compatible executable with -Python."
                }
            } elseif (Test-PythonVersion 'python') {
                $Python = 'python'
            } elseif (Test-PythonVersion 'python3.12') {
                $Python = 'python3.12'
            } elseif (Test-PythonVersion 'py' @('-3.12')) {
                $Python = 'py'
                $launcherArguments = @('-3.12')
            } elseif (Test-PythonVersion 'py' @('-3')) {
                $Python = 'py'
                $launcherArguments = @('-3')
            } else {
                throw "Python 3.12+ required. Use -Python <path>, or create .venv with uv venv --python 3.12."
            }
            Invoke-NativeCommand $Python ($launcherArguments + @('-m', 'venv', $virtualEnvironment))
        }
        $installArguments = @('-m', 'pip', 'install', '-e', '.')
        if ($Dev) {
            if (-not (& $localPython -m pip install --help | Select-String -SimpleMatch '--group')) {
                Invoke-NativeCommand $localPython @('-m', 'pip', 'install', '--upgrade', 'pip>=25.1')
            }
            $installArguments += @('--group', 'dev')
        }
        Invoke-NativeCommand $localPython $installArguments
        Invoke-NativeCommand 'npm.cmd' @(
            '--prefix', 'apps/web', 'ci', '--workspaces=false', '--no-audit', '--no-fund'
        )
        return
    }

    if ($Command -ne 'web' -and -not $Python) {
        $Python = if (Test-Path -LiteralPath $localPython) { $localPython } else { 'python' }
    }

    if ($Command -eq 'web') {
        $runtimeEnvironment = @{
            VITE_API_BASE_URL = '/api'
            API_PROXY_TARGET = $localApi
        }
        Write-Host "Web http://127.0.0.1:$WebPort/?patient=P-1001 (API $localApi)"
    } else {
        $databaseFile = if ([IO.Path]::IsPathRooted($DatabasePath)) {
            $DatabasePath
        } else {
            Join-Path $repository $DatabasePath
        }
        $databaseFile = [IO.Path]::GetFullPath($databaseFile)
        if ($Command -eq 'seed') {
            [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($databaseFile))
        } elseif (-not (Test-Path -LiteralPath $databaseFile -PathType Leaf)) {
            throw "Demo database not found at $databaseFile. Run seed with the same -DatabasePath first."
        }
        $runtimeEnvironment = @{
            DATABASE_URL = 'sqlite+pysqlite:///' + $databaseFile.Replace('\', '/')
            DEMO_RUNTIME_ENABLED = 'true'
            API_PORT = [string] $ApiPort
            WEB_PORT = [string] $WebPort
        }
        Write-Host "Demo database $databaseFile"
    }

    foreach ($name in $runtimeEnvironment.Keys) {
        $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $runtimeEnvironment[$name], 'Process')
    }

    switch ($Command) {
        'seed' {
            Invoke-NativeCommand $Python @('-m', 'alembic', 'upgrade', 'head')
            Invoke-NativeCommand $Python @('-m', 'packages.fixtures.live')
        }
        'api' {
            Write-Host "API $localApi"
            Invoke-NativeCommand $Python @(
                '-m', 'uvicorn', 'apps.api.app.main:app', '--host', '127.0.0.1', '--port', $ApiPort
            )
        }
        'worker' {
            Invoke-NativeCommand $Python @('-m', 'apps.worker.worker')
        }
        'mcp' {
            Write-Host "MCP http://127.0.0.1:$McpPort/mcp"
            Invoke-NativeCommand $Python @('-m', 'apps.mcp_server.mcp_server.server', '--port', $McpPort)
        }
        'web' {
            Set-Location -LiteralPath 'apps/web'
            Invoke-NativeCommand 'node' @(
                './node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', $WebPort, '--strictPort'
            )
        }
    }
} finally {
    foreach ($name in $savedEnvironment.Keys) {
        if ($null -eq $savedEnvironment[$name]) {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
        }
    }
    Pop-Location
}
