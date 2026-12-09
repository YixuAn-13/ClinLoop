<#
.SYNOPSIS
Launch the local classroom demo. Stop all four services with Ctrl+C.

.EXAMPLE
.\scripts\start_demo.ps1 -Fresh:$false
#>
[CmdletBinding()]
param(
    [ValidateSet('scripted', 'http')]
    [string] $Mode = 'scripted',
    [ValidateSet('fixed', 'dynamic')]
    [string] $InvestigationMode = 'dynamic',
    [switch] $WithMcp = $true,
    [switch] $Fresh = $true,
    [ValidateRange(1, 65535)]
    [int] $ApiPort = 8000,
    [ValidateRange(1, 65535)]
    [int] $WebPort = 5173,
    [ValidateRange(1, 65535)]
    [int] $McpPort = 8001,
    [string] $DatabasePath = 'artifacts/demo-live.sqlite3'
)

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo '.venv/Scripts/python.exe'
$web = Join-Path $repo 'apps/web'
$apiUrl = "http://127.0.0.1:$ApiPort"
$webUrl = "http://127.0.0.1:$WebPort"
$mcpUrl = "http://127.0.0.1:$McpPort/mcp"
$processes = [ordered]@{}
$previous = @{}

function Start-DemoService {
    param([string] $Name, [string] $Executable, [string[]] $Arguments, [string] $Directory)
    $processes[$Name] = Start-Process -FilePath $Executable -ArgumentList $Arguments `
        -WorkingDirectory $Directory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$Name.stdout.log") `
        -RedirectStandardError (Join-Path $logs "$Name.stderr.log")
}

function Assert-Running {
    foreach ($entry in $processes.GetEnumerator()) {
        if ($entry.Value.HasExited) {
            throw "$($entry.Key) exited with code $($entry.Value.ExitCode). Logs: $logs"
        }
    }
}

function Wait-ForService {
    param([string] $Name, [scriptblock] $Probe)
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt 15) {
        Assert-Running
        try {
            & $Probe
            return
        } catch {
            Start-Sleep -Milliseconds 200
        }
    }
    throw "$Name did not become ready. Logs: $logs"
}

Push-Location -LiteralPath $repo
try {
    if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or
        -not (Test-Path -LiteralPath (Join-Path $web 'node_modules/vite/bin/vite.js'))) {
        throw 'Run .\scripts\dev.ps1 install -Dev first.'
    }
    $node = (Get-Command node -CommandType Application | Select-Object -First 1).Source
    $ports = @($ApiPort, $WebPort)
    if ($WithMcp) { $ports += $McpPort }
    if (($ports | Select-Object -Unique).Count -ne $ports.Count) {
        throw 'Choose different API, Web and MCP ports.'
    }
    foreach ($port in $ports) {
        $probe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $port)
        try { $probe.Start() } finally { $probe.Stop() }
    }

    & "$PSScriptRoot/dev.ps1" seed -DatabasePath $DatabasePath
    $databaseFile = if ([IO.Path]::IsPathRooted($DatabasePath)) {
        [IO.Path]::GetFullPath($DatabasePath)
    } else {
        [IO.Path]::GetFullPath((Join-Path $repo $DatabasePath))
    }
    $logs = Join-Path $repo ("artifacts/demo-logs/" + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    [void][IO.Directory]::CreateDirectory($logs)
    $settings = @{
        DATABASE_URL = 'sqlite+pysqlite:///' + $databaseFile.Replace('\', '/')
        DEMO_RUNTIME_ENABLED = 'true'
        CLINLOOP_DECISION_MODE = $Mode
        CLINLOOP_INVESTIGATION_MODE = $InvestigationMode
        # Windows PowerShell removes empty environment variables, allowing .env to take over.
        CLINLOOP_MCP_ENDPOINT = if ($WithMcp) { $mcpUrl } else { ' ' }
        VITE_API_BASE_URL = '/api'
        API_PROXY_TARGET = $apiUrl
    }
    foreach ($key in $settings.Keys) {
        $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
        [Environment]::SetEnvironmentVariable($key, $settings[$key], 'Process')
    }
    if ($WithMcp) {
        Start-DemoService 'mcp' $python @('-m', 'apps.mcp_server.mcp_server.server', '--port', $McpPort) $repo
        Wait-ForService 'MCP' {
            $socket = [Net.Sockets.TcpClient]::new()
            try { $socket.Connect('127.0.0.1', $McpPort) } finally { $socket.Dispose() }
        }
    }
    Start-DemoService 'api' $python @('-m', 'uvicorn', 'apps.api.app.main:app', '--host', '127.0.0.1', '--port', $ApiPort) $repo
    Wait-ForService 'API' { Invoke-RestMethod "$apiUrl/readyz" -TimeoutSec 2 | Out-Null }
    if ($Fresh) {
        Invoke-RestMethod "$apiUrl/api/v1/demo/scenario/reset" -Method Post -TimeoutSec 10 | Out-Null
    }
    Start-DemoService 'worker' $python @('-m', 'apps.worker.worker') $repo
    Start-DemoService 'web' $node @('./node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', $WebPort, '--strictPort') $web
    Wait-ForService 'Web' { Invoke-RestMethod "$webUrl/api/v1/demo/status" -TimeoutSec 2 | Out-Null }
    Write-Host "Overview:  $webUrl/?view=overview"
    Write-Host "Workbench: $webUrl/?patient=P-1001"
    Write-Host "Mode: $Mode / $InvestigationMode"
    Write-Host "Logs: $logs"
    Write-Host 'Press Ctrl+C to stop.'
    while ($true) {
        Assert-Running
        Start-Sleep -Milliseconds 500
    }
} finally {
    foreach ($process in $processes.Values) {
        if (-not $process.HasExited) {
            & taskkill.exe /PID $process.Id /T /F 2>$null | Out-Null
        }
        $process.Dispose()
    }
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
    }
    Pop-Location
}
